from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from datamesh.domain.search import (
    SearchDocument,
    SearchHit,
    SearchQuery,
    SearchResult,
    normalize_search_text,
    validate_search_document,
)
from datamesh.ports.search import SearchPort

_WORD_RE = re.compile(r"[a-z0-9_]+")


def _safe_fts5_match_expr(raw_query: str) -> str:
    """Tokenize and quote words for FTS5 MATCH so hyphens/punctuation never raise syntax errors."""
    norm = normalize_search_text(raw_query)
    words = _WORD_RE.findall(norm)
    if not words:
        return ""
    return " ".join(f'"{w}"*' if len(w) >= 3 else f'"{w}"' for w in words)


class SQLiteFTS5SearchAdapter(SearchPort):
    """Embedded SQLite FTS5 SearchPort adapter (zero external server, WAL mode)."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path = str(db_path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._has_fts5 = False
        self._init_schema()

    @property
    def name(self) -> str:
        return "sqlite-fts5"

    def _init_schema(self) -> None:
        with self._lock:
            if self._db_path != ":memory:":
                try:
                    self._conn.execute("PRAGMA journal_mode=WAL;")
                except sqlite3.OperationalError:
                    pass
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS okf_search_docs (
                    id TEXT PRIMARY KEY,
                    doc_kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    uri TEXT NOT NULL DEFAULT '',
                    domain TEXT NOT NULL DEFAULT '',
                    nature TEXT NOT NULL DEFAULT '',
                    access_layer TEXT NOT NULL DEFAULT 'L0',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    skos_json TEXT NOT NULL DEFAULT '[]',
                    refs_json TEXT NOT NULL DEFAULT '[]',
                    published_at TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    norm_blob TEXT NOT NULL DEFAULT ''
                )
                """
            )
            try:
                self._conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS okf_search_fts USING fts5(
                        id UNINDEXED,
                        title,
                        content,
                        tags,
                        skos_concepts,
                        domain,
                        tokenize='unicode61 remove_diacritics 2'
                    )
                    """
                )
                self._has_fts5 = True
            except sqlite3.OperationalError:
                self._has_fts5 = False
            self._conn.commit()

    def health(self) -> bool:
        with self._lock:
            self._conn.execute("SELECT 1").fetchone()
            return True

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def index(self, docs: Sequence[SearchDocument | dict]) -> int:
        validated = [validate_search_document(d) for d in docs]
        if not validated:
            return 0
        with self._lock:
            cur = self._conn.cursor()
            for d in validated:
                tags_text = " ".join(d.tags)
                skos_text = " ".join(d.skos_concepts)
                norm_blob = normalize_search_text(
                    f"{d.title} {d.content} {tags_text} {skos_text} {d.domain}"
                )
                cur.execute(
                    """
                    INSERT INTO okf_search_docs (
                        id, doc_kind, title, content, uri, domain, nature,
                        access_layer, tags_json, skos_json, refs_json,
                        published_at, metadata_json, norm_blob
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        doc_kind=excluded.doc_kind,
                        title=excluded.title,
                        content=excluded.content,
                        uri=excluded.uri,
                        domain=excluded.domain,
                        nature=excluded.nature,
                        access_layer=excluded.access_layer,
                        tags_json=excluded.tags_json,
                        skos_json=excluded.skos_json,
                        refs_json=excluded.refs_json,
                        published_at=excluded.published_at,
                        metadata_json=excluded.metadata_json,
                        norm_blob=excluded.norm_blob
                    """,
                    (
                        d.id,
                        d.doc_kind,
                        d.title,
                        d.content,
                        d.uri,
                        d.domain,
                        d.nature,
                        d.access_layer,
                        json.dumps(list(d.tags)),
                        json.dumps(list(d.skos_concepts)),
                        json.dumps(list(d.references)),
                        d.published_at,
                        json.dumps(d.metadata),
                        norm_blob,
                    ),
                )
                if self._has_fts5:
                    cur.execute("DELETE FROM okf_search_fts WHERE id = ?", (d.id,))
                    cur.execute(
                        "INSERT INTO okf_search_fts (id, title, content, tags, skos_concepts, domain) VALUES (?, ?, ?, ?, ?, ?)",
                        (
                            d.id,
                            normalize_search_text(d.title),
                            normalize_search_text(d.content),
                            normalize_search_text(tags_text),
                            normalize_search_text(skos_text),
                            normalize_search_text(d.domain),
                        ),
                    )
            self._conn.commit()
        return len(validated)

    def delete(self, ids: Sequence[str]) -> None:
        clean_ids = [str(i).strip() for i in ids if str(i).strip()]
        if not clean_ids:
            return
        with self._lock:
            placeholders = ",".join("?" for _ in clean_ids)
            self._conn.execute(f"DELETE FROM okf_search_docs WHERE id IN ({placeholders})", clean_ids)
            if self._has_fts5:
                self._conn.execute(f"DELETE FROM okf_search_fts WHERE id IN ({placeholders})", clean_ids)
            self._conn.commit()

    @staticmethod
    def _row_to_doc(row: sqlite3.Row) -> SearchDocument:
        return SearchDocument(
            id=row["id"],
            doc_kind=row["doc_kind"],
            title=row["title"],
            content=row["content"],
            uri=row["uri"],
            domain=row["domain"],
            nature=row["nature"],
            access_layer=row["access_layer"],
            tags=tuple(json.loads(row["tags_json"] or "[]")),
            skos_concepts=tuple(json.loads(row["skos_json"] or "[]")),
            references=tuple(json.loads(row["refs_json"] or "[]")),
            published_at=row["published_at"],
            metadata=json.loads(row["metadata_json"] or "{}"),
        )

    def search(self, query: SearchQuery | str) -> SearchResult:
        t0 = time.monotonic()
        q = (SearchQuery(query=query) if isinstance(query, str) else query).normalized()
        q_str = q.query.strip()
        match_all = q_str == "" or q_str == "*"

        where_clauses: List[str] = []
        params: List[Any] = []

        layer_ph = ",".join("?" for _ in q.allowed_layers)
        where_clauses.append(f"d.access_layer IN ({layer_ph})")
        params.extend(q.allowed_layers)

        if q.doc_kinds:
            dk_lower = [x.strip().lower() for x in q.doc_kinds]
            where_clauses.append(f"LOWER(d.doc_kind) IN ({','.join('?' for _ in dk_lower)})")
            params.extend(dk_lower)
        if q.domains:
            dom_norm = [normalize_search_text(x) for x in q.domains]
            # Filter domains using case/accent-insensitive check after fetch or exact SQL
            _ = dom_norm
        if q.natures:
            nat_lower = [x.strip().lower() for x in q.natures]
            where_clauses.append(f"LOWER(d.nature) IN ({','.join('?' for _ in nat_lower)})")
            params.extend(nat_lower)

        where_sql = " AND ".join(where_clauses)
        match_expr = "" if match_all else _safe_fts5_match_expr(q_str)

        with self._lock:
            if not match_all and self._has_fts5 and match_expr:
                sql = (
                    f"SELECT d.*, -bm25(okf_search_fts, 0.0, 3.0, 1.0, 2.0, 2.0, 1.5) AS rank_score "
                    f"FROM okf_search_fts f JOIN okf_search_docs d ON d.id = f.id "
                    f"WHERE okf_search_fts MATCH ? AND {where_sql} "
                    f"ORDER BY rank_score DESC, d.id ASC"
                )
                rows = self._conn.execute(sql, [match_expr] + params).fetchall()
            else:
                sql = f"SELECT d.*, 1.0 AS rank_score FROM okf_search_docs d WHERE {where_sql} ORDER BY d.id ASC"
                rows = self._conn.execute(sql, params).fetchall()

        tokens = normalize_search_text(q_str).split() if not match_all else []
        dom_filter = {normalize_search_text(x) for x in q.domains}
        tag_filter = {normalize_search_text(x) for x in q.tags}

        filtered_hits: List[SearchHit] = []
        facets: Dict[str, Dict[str, int]] = {}
        for row in rows:
            doc = self._row_to_doc(row)
            if dom_filter and normalize_search_text(doc.domain) not in dom_filter:
                continue
            if tag_filter:
                doc_tag_set = {normalize_search_text(t) for t in doc.tags}
                if not (doc_tag_set & tag_filter):
                    continue
            if not match_all and not self._has_fts5:
                blob = row["norm_blob"]
                if not all(tok in blob for tok in tokens):
                    continue
            if q.facet_by:
                for f in q.facet_by:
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

            score = float(row["rank_score"]) if row["rank_score"] is not None else 1.0
            if score <= 0:
                score = 1.0
            hl: Dict[str, str] = {}
            if doc.title:
                hl["title"] = doc.title
            if doc.content:
                hl["content"] = doc.content[:180]
            filtered_hits.append(SearchHit(document=doc, score=score, highlights=hl))

        total = len(filtered_hits)
        paged = tuple(filtered_hits[q.offset : q.offset + q.limit])
        took_ms = int((time.monotonic() - t0) * 1000)
        return SearchResult(
            query=q.query,
            engine=self.name,
            total=total,
            hits=paged,
            facets=facets,
            took_ms=took_ms,
        )
